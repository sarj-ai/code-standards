import ast
import re
from typing import TYPE_CHECKING, Final, Literal, final, override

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
from sarj_python_lint.rules._ast_index import NodeIndex, has_own_yield, walk as walk_ast
from sarj_python_lint.rules._nonempty_guards import (
    assigned_value,
    in_try_except,
    is_builtin_call,
    is_provably_nonempty,
)
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Sequence

    from sarj_python_lint._file_context import PythonFileContext


type _GeneratorKind = Literal["genexp", "async_func", "func"]

_NEXT_NAMES: Final = frozenset({"anext", "next"})
_NEXT_TOKEN_RE: Final = re.compile(r"next\s*\(")
_STOP_ITERATION_EXCEPTIONS: Final = frozenset({"BaseException", "Exception", "StopIteration"})
_STOP_ASYNC_ITERATION_EXCEPTIONS: Final = frozenset({"BaseException", "Exception", "StopAsyncIteration"})
_ITERTOOLS_SOURCES: Final = frozenset({"itertools"})
_SINGLE_ARG_WRAPPERS: Final = frozenset({"enumerate", "iter", "reversed"})
_FILTER_ARITY: Final = 2
_MIN_MAP_ARGS: Final = 2
_REPEAT_UNBOUNDED_POSITIONAL_ARGS: Final = 2

_BAD_EXAMPLE = """\
def find_primary_route(routes: list[dict[str, object]]) -> dict[str, object]:
    return next(route for route in routes if route.get("primary"))
"""

_GOOD_EXAMPLE = """\
def find_primary_route(routes: list[dict[str, object]]) -> dict[str, object]:
    route = next((route for route in routes if route.get("primary")), None)
    if route is None:
        raise ValueError("No primary route configured")
    return route
"""


@final
class NoUnguardedNext(ProjectRule):
    id = "no-unguarded-next"
    code = "SARJ717"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Provide a default or explicit StopIteration/StopAsyncIteration guard for single-argument next() and anext() calls that can exhaust.",
        rationale=(
            "Single-argument `next(it)` and `anext(ait)` raise `StopIteration` or `StopAsyncIteration` when empty. "
            "On generator expressions or unguarded iterator wrappers (`iter`, `aiter`, `filter`, `reversed`, "
            "`enumerate`, `map`, `zip`) this crashes unexpectedly; inside a generator function, generator expression, "
            "or async generator (when directly awaited), PEP 479 and PEP 525 convert an uncaught exhaustion error "
            "into `RuntimeError`."
        ),
        remediation=(
            "Pass an explicit default (`next(it, None)` or `anext(ait, None)`) and handle absence explicitly, guard "
            "non-emptiness (such as `if items:` or `if any(...):`) before advancing, or catch `StopIteration` / "
            "`StopAsyncIteration` with `try`/`except` or `contextlib.suppress`."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Flags single-argument builtin `next(it)` and `anext(ait)` calls in production code when not guarded by `try ... except` or `contextlib.suppress` and either: inside a generator function or generator expression (`next()`) or directly awaited inside an async generator (`await anext()`), passed a generator expression without a non-emptiness guard, or passed an unguarded iterator wrapper (`iter`, `aiter`, `filter`, `reversed`, `enumerate`, `map`, `zip`).",
            "Exempts provably infinite iterators (`itertools.count`, `itertools.cycle` over a provably non-empty iterable, unbounded `itertools.repeat`), a single `next(group)` over a fresh `itertools.groupby` group iterator, non-empty literals and constants, dominating non-emptiness guards (`if x:`, `if len(x) == 1:`, `if not x: return/raise`, `if any(...)` over re-iterable collections), and non-awaited `anext(...)` coroutines scheduled onto tasks/futures.",
            "Test files, test-support modules, and generated files are excluded.",
        ),
        examples={
            "filtered-next-without-default": RuleExample(
                title="Single-argument next() over a filtered generator expression can raise StopIteration",
                outcome=ExampleOutcome.MATCH,
                files={"app/routing.py": _BAD_EXAMPLE},
                focus_path="app/routing.py",
                expected_count=1,
                public=True,
            ),
            "next-with-explicit-default": RuleExample(
                title="Pass an explicit default to next() and handle absence",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/routing.py": _GOOD_EXAMPLE},
                focus_path="app/routing.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            is_test_path(context.path)
            or is_test_support_path(context.path)
            or not _has_next_call(context.symbol_source)
            or (tree := context.tree) is None
        ):
            return []
        candidates = _candidate_next_calls(context, tree)
        if not candidates or context.generated:
            return []
        generator_cache: dict[ast.AST, bool] = {}
        return [
            finding
            for call in candidates
            if (finding := _check_next_call(call, context, self.code, generator_cache)) is not None
        ]


def _has_next_call(source: str) -> bool:
    if "next" not in source:
        return False
    for match in _NEXT_TOKEN_RE.finditer(source):
        start = match.start()
        if start == 0:
            return True
        prev = source[start - 1]
        if prev == "a":
            if start == 1:
                return True
            prev = source[start - 2]
        if prev not in {".", "_"} and not prev.isalnum():
            return True
    return False


def _candidate_next_calls(context: PythonFileContext, tree: ast.Module) -> list[ast.Call]:
    calls = (
        context.nodes(ast.Call)
        if NodeIndex.shared(tree) is not None
        else (node for node in walk_ast(tree) if isinstance(node, ast.Call))
    )
    return [
        call
        for call in calls
        if len(call.args) == 1
        and not call.keywords
        and not isinstance(call.args[0], ast.Starred)
        and isinstance(call.func, ast.Name)
        and call.func.id in _NEXT_NAMES
    ]


def _check_next_call(
    call: ast.Call,
    context: PythonFileContext,
    code: str,
    generator_cache: dict[ast.AST, bool],
) -> Diagnostic | None:
    if not isinstance(call.func, ast.Name):
        return None
    message = (
        _sync_next_message(call, context, generator_cache)
        if call.func.id == "next"
        else _async_next_message(call, context, generator_cache)
    )
    if message is None:
        return None
    return Diagnostic(
        path=context.path,
        line=call.lineno,
        col=call.col_offset + 1,
        code=code,
        severity=Severity.ERROR,
        message=message,
    )


def _sync_next_message(
    call: ast.Call,
    context: PythonFileContext,
    generator_cache: dict[ast.AST, bool],
) -> str | None:
    arg = call.args[0]
    if _enclosing_generator_kind(call, context, generator_cache) is not None:
        return _generator_next_message(arg, call, context)
    if isinstance(arg, ast.GeneratorExp):
        return _genexp_next_message(arg, call, context)
    if isinstance(arg, ast.Call) and (wrapper := _unguarded_wrapper_name(arg, call, context)) is not None:
        if wrapper == "filter":
            return (
                "Single-argument `next(filter(...))` raises `StopIteration` when no item matches; "
                "pass an explicit default (`next(filter(...), None)`) and handle absence."
            )
        return (
            f"Single-argument `next({wrapper}(...))` raises `StopIteration` on an empty iterable; "
            f"guard non-emptiness or pass a default (`next({wrapper}(...), None)`)."
        )
    return None


def _generator_next_message(arg: ast.expr, call: ast.Call, context: PythonFileContext) -> str | None:
    if (
        in_try_except(call, context, _STOP_ITERATION_EXCEPTIONS)
        or _is_guaranteed_next_target(arg, call, context)
        or not is_builtin_call(call, "next", context)
    ):
        return None
    return (
        "Single-argument `next()` inside a generator converts `StopIteration` into `RuntimeError` (PEP 479); "
        "pass an explicit default (`next(it, None)`) or catch `StopIteration`."
    )


def _is_guaranteed_next_target(arg: ast.expr, call: ast.Call, context: PythonFileContext) -> bool:
    return (
        _is_infinite_iterator(arg, call, context)
        or _is_fresh_groupby_iterator(arg, call, context)
        or (isinstance(arg, ast.GeneratorExp | ast.Call) and is_provably_nonempty(arg, call, context))
    )


def _genexp_next_message(arg: ast.GeneratorExp, call: ast.Call, context: PythonFileContext) -> str | None:
    if (
        in_try_except(call, context, _STOP_ITERATION_EXCEPTIONS)
        or is_provably_nonempty(arg, call, context)
        or not is_builtin_call(call, "next", context)
    ):
        return None
    if any(gen.ifs for gen in arg.generators):
        return (
            "Single-argument `next()` on a filtered generator expression raises `StopIteration` when no item matches; "
            "pass an explicit default (`next(..., None)`) and handle absence."
        )
    return (
        "Single-argument `next()` on a generator expression raises `StopIteration` on an empty iterable; "
        "guard non-emptiness or pass a default (`next(..., None)`)."
    )


def _unguarded_wrapper_name(arg: ast.Call, call: ast.Call, context: PythonFileContext) -> str | None:
    if not isinstance(arg.func, ast.Name):
        return None
    wrapper = arg.func.id
    if (iterables := _wrapper_iterables(arg, wrapper)) is None:
        return None
    if (
        in_try_except(call, context, _STOP_ITERATION_EXCEPTIONS)
        or (bool(iterables) and all(is_provably_nonempty(iterable, call, context) for iterable in iterables))
        or not (is_builtin_call(call, "next", context) and is_builtin_call(arg, wrapper, context))
    ):
        return None
    return wrapper


def _wrapper_iterables(arg: ast.Call, wrapper: str) -> Sequence[ast.expr] | None:
    if wrapper in _SINGLE_ARG_WRAPPERS:
        return (
            arg.args if len(arg.args) == 1 and not arg.keywords and not isinstance(arg.args[0], ast.Starred) else None
        )
    if wrapper == "filter":
        valid = len(arg.args) == _FILTER_ARITY and not arg.keywords and not _has_starred(arg.args)
        return () if valid else None
    if wrapper == "map":
        valid = len(arg.args) >= _MIN_MAP_ARGS and not arg.keywords and not _has_starred(arg.args)
        return arg.args[1:] if valid else None
    if wrapper == "zip":
        valid = bool(arg.args) and not _has_starred(arg.args) and all(kw.arg == "strict" for kw in arg.keywords)
        return arg.args if valid else None
    return None


def _has_starred(args: Sequence[ast.expr]) -> bool:
    return any(isinstance(arg, ast.Starred) for arg in args)


def _async_next_message(
    call: ast.Call,
    context: PythonFileContext,
    generator_cache: dict[ast.AST, bool],
) -> str | None:
    arg = call.args[0]
    in_async_gen = _enclosing_generator_kind(call, context, generator_cache) in {"async_func", "genexp"} and isinstance(
        context.parents.get(call), ast.Await
    )
    if in_async_gen:
        return _async_generator_anext_message(arg, call, context)
    if isinstance(arg, ast.GeneratorExp) and any(gen.ifs for gen in arg.generators):
        return _filtered_anext_message(call, context)
    if _is_aiter_call(arg):
        return _aiter_anext_message(arg, call, context)
    return None


def _is_aiter_call(expr: ast.expr) -> bool:
    return (
        isinstance(expr, ast.Call)
        and len(expr.args) == 1
        and not expr.keywords
        and not isinstance(expr.args[0], ast.Starred)
        and isinstance(expr.func, ast.Name)
        and expr.func.id == "aiter"
    )


def _async_generator_anext_message(arg: ast.expr, call: ast.Call, context: PythonFileContext) -> str | None:
    if in_try_except(call, context, _STOP_ASYNC_ITERATION_EXCEPTIONS):
        return None
    if (
        isinstance(arg, ast.Call)
        and _is_aiter_call(arg)
        and is_provably_nonempty(arg.args[0], call, context)
        and is_builtin_call(arg, "aiter", context)
    ) or not is_builtin_call(call, "anext", context):
        return None
    return (
        "Single-argument `await anext()` inside an async generator converts `StopAsyncIteration` into "
        "`RuntimeError` (PEP 525); pass an explicit default (`anext(ait, None)`) or catch `StopAsyncIteration`."
    )


def _filtered_anext_message(call: ast.Call, context: PythonFileContext) -> str | None:
    if in_try_except(call, context, _STOP_ASYNC_ITERATION_EXCEPTIONS) or not is_builtin_call(call, "anext", context):
        return None
    return (
        "Single-argument `anext()` on a filtered generator expression raises `StopAsyncIteration` when no item "
        "matches; pass an explicit default (`anext(..., None)`) and handle absence."
    )


def _aiter_anext_message(arg: ast.expr, call: ast.Call, context: PythonFileContext) -> str | None:
    if not isinstance(arg, ast.Call):
        return None
    if (
        in_try_except(call, context, _STOP_ASYNC_ITERATION_EXCEPTIONS)
        or is_provably_nonempty(arg.args[0], call, context)
        or not (is_builtin_call(call, "anext", context) and is_builtin_call(arg, "aiter", context))
    ):
        return None
    return (
        "Single-argument `anext(aiter(...))` raises `StopAsyncIteration` on an empty async iterable; "
        "guard non-emptiness or pass a default (`anext(aiter(...), None)`)."
    )


def _enclosing_generator_kind(
    call: ast.Call,
    context: PythonFileContext,
    generator_cache: dict[ast.AST, bool],
) -> _GeneratorKind | None:
    current: ast.AST = call
    while (parent := context.parents.get(current)) is not None:
        match parent:
            case ast.Lambda():
                return None
            case ast.comprehension() if current is parent.iter:
                grandparent = context.parents.get(parent)
                if isinstance(grandparent, ast.GeneratorExp) and grandparent.generators[0] is parent:
                    current = grandparent
                    continue
            case ast.GeneratorExp():
                return "genexp"
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                cached = generator_cache.get(parent)
                if cached is None:
                    cached = has_own_yield(parent)
                    generator_cache[parent] = cached
                if not cached:
                    return None
                return "async_func" if isinstance(parent, ast.AsyncFunctionDef) else "func"
            case _:
                pass
        current = parent
    return None


def _is_fresh_groupby_iterator(expr: ast.expr, call: ast.Call, context: PythonFileContext) -> bool:
    if not isinstance(expr, ast.Name) or "groupby" not in context.source:
        return False
    name = expr.id
    current: ast.AST = call
    while (parent := context.parents.get(current)) is not None:
        match parent:
            case (
                ast.FunctionDef()
                | ast.AsyncFunctionDef()
                | ast.Lambda()
                | ast.While()
                | ast.AsyncFor()
                | ast.ListComp()
                | ast.SetComp()
                | ast.DictComp()
            ):
                return False
            case ast.GeneratorExp(generators=generators):
                if any(_binds_groupby_group(gen.target, gen.iter, name, context) for gen in generators):
                    return _single_name_load_in(parent, name, expr)
                return False
            case ast.For(target=target, iter=iter_expr, body=body) if current in body:
                if _binds_groupby_group(target, iter_expr, name, context):
                    return _single_name_load_in(parent, name, expr)
                return False
            case _:
                pass
        current = parent
    return False


def _binds_groupby_group(target: ast.expr, iter_expr: ast.expr, name: str, context: PythonFileContext) -> bool:
    match target:
        case ast.Tuple(elts=[_, ast.Name(id=group_name)]) | ast.List(elts=[_, ast.Name(id=group_name)]) if (
            group_name == name and isinstance(iter_expr, ast.Call)
        ):
            return context.imports.resolved_symbol(iter_expr.func, sources=_ITERTOOLS_SOURCES) == "groupby"
        case _:
            return False


def _single_name_load_in(root: ast.AST, name: str, target_expr: ast.Name) -> bool:
    loads = [
        node
        for node in walk_ast(root)
        if isinstance(node, ast.Name) and node.id == name and isinstance(node.ctx, ast.Load)
    ]
    return loads == [target_expr]


def _is_infinite_iterator(expr: ast.expr, at: ast.AST, context: PythonFileContext) -> bool:
    if "itertools" not in context.source:
        return False
    if _is_infinite_itertools_call(expr, at, context):
        return True
    if not isinstance(expr, ast.Name):
        return False
    if (binding := context.static_resource_provenance.binding(expr.id, at)) is None:
        return False
    if (value := assigned_value(context.parents.get(binding), binding)) is None:
        return False
    scope = context.static_resource_provenance.scope(binding)
    if scope is context.tree:
        return expr.id not in context.static_resource_provenance.mutated and _is_infinite_itertools_call(
            value, binding, context
        )
    if isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef):
        bindings = context.runtime_bindings.lookup(scope, expr.id)
        return (
            bool(bindings)
            and len(bindings) == 1
            and bindings[0] is binding
            and _is_infinite_itertools_call(value, binding, context)
        )
    return False


def _is_infinite_itertools_call(expr: ast.expr, at: ast.AST, context: PythonFileContext) -> bool:
    if not isinstance(expr, ast.Call):
        return False
    symbol = context.imports.resolved_symbol(expr.func, sources=_ITERTOOLS_SOURCES)
    if symbol == "count":
        return True
    if symbol == "cycle":
        return (
            len(expr.args) == 1
            and not expr.keywords
            and not isinstance(expr.args[0], ast.Starred)
            and is_provably_nonempty(expr.args[0], at, context)
        )
    if symbol == "repeat":
        return _is_infinite_repeat_call(expr)
    return False


def _is_infinite_repeat_call(expr: ast.Call) -> bool:
    if not expr.args or isinstance(expr.args[0], ast.Starred):
        return False
    if len(expr.args) == 1:
        if any(kw.arg is None for kw in expr.keywords):
            return False
        times_kws = [kw for kw in expr.keywords if kw.arg == "times"]
        return not times_kws or (
            len(times_kws) == 1 and isinstance(times_kws[0].value, ast.Constant) and times_kws[0].value.value is None
        )
    if len(expr.args) == _REPEAT_UNBOUNDED_POSITIONAL_ARGS and not expr.keywords:
        return isinstance(expr.args[1], ast.Constant) and expr.args[1].value is None
    return False
