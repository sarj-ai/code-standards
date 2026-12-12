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
from sarj_python_lint.rules._nonempty_guards import (
    enclosing_function,
    in_try_except,
    is_builtin_call,
    is_provably_nonempty,
)
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_STOP_ITERATION_EXCEPTIONS: Final = frozenset({"Exception", "StopIteration"})
_ITERTOOLS_SOURCES: Final = frozenset({"itertools"})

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
class NoUnguardedNext(Rule):
    id = "no-unguarded-next"
    code = "SARJ717"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Provide a default or explicit StopIteration guard for single-argument next() calls that can exhaust.",
        rationale=(
            "Single-argument `next(it)` raises `StopIteration` when the iterator is empty. On filtered generator "
            "expressions and unguarded `iter(x)` calls this crashes unexpectedly; inside a generator function, "
            "PEP 479 converts an uncaught `StopIteration` into `RuntimeError: generator raised StopIteration`."
        ),
        remediation=(
            "Pass an explicit default (`next(it, None)`) and handle `None` explicitly, guard non-emptiness before "
            "`next(iter(x))`, or catch `StopIteration` in a `try`/`except` block."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Flags single-argument builtin `next(it)` calls in production code when not enclosed in `try ... except StopIteration` and either: inside a generator function (`yield` / `yield from`), passed a filtered generator expression (`next(x for x in xs if cond)`), or passed `iter(x)` without a provable non-emptiness guard.",
            "Exempts provably infinite iterators (`itertools.count`, `itertools.cycle`, single-argument `itertools.repeat`), non-empty literals and constants, and dominating non-emptiness guards (`if x:`, `if len(x) == 1:`, `if not x: return/raise`).",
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
            context.tree is None
            or context.generated
            or is_test_path(context.path)
            or is_test_support_path(context.path)
            or "next(" not in context.source
        ):
            return []
        generator_cache: dict[ast.AST, bool] = {}
        diagnostics: list[Diagnostic] = []
        for call in context.nodes(ast.Call):
            if len(call.args) != 1 or call.keywords or isinstance(call.args[0], ast.Starred):
                continue
            if not is_builtin_call(call, "next", context):
                continue
            if in_try_except(call, context, _STOP_ITERATION_EXCEPTIONS):
                continue
            arg = call.args[0]
            if _is_infinite_iterator(arg, call, context):
                continue
            reason = _hazard_reason(arg, call, context, generator_cache)
            if reason is None:
                continue
            diagnostics.append(
                Diagnostic(
                    path=context.path,
                    line=call.lineno,
                    col=call.col_offset + 1,
                    code=self.code,
                    severity=Severity.WARNING,
                    message=reason,
                )
            )
        return diagnostics


def _hazard_reason(
    arg: ast.expr,
    call: ast.Call,
    context: PythonFileContext,
    generator_cache: dict[ast.AST, bool],
) -> str | None:
    func = enclosing_function(call, context)
    in_generator = func is not None and _is_generator_function(func, generator_cache)
    if in_generator and not _is_guarded_iter_arg(arg, call, context):
        return (
            "Single-argument `next()` inside a generator converts `StopIteration` into `RuntimeError` (PEP 479); "
            "pass an explicit default (`next(it, None)`) or catch `StopIteration`."
        )
    if isinstance(arg, ast.GeneratorExp) and any(gen.ifs for gen in arg.generators):
        return (
            "Single-argument `next()` on a filtered generator expression raises `StopIteration` when no item matches; "
            "pass an explicit default (`next(..., None)`) and handle absence."
        )
    if (
        isinstance(arg, ast.Call)
        and len(arg.args) == 1
        and not arg.keywords
        and is_builtin_call(arg, "iter", context)
        and not is_provably_nonempty(arg.args[0], call, context)
    ):
        return (
            "Single-argument `next(iter(...))` raises `StopIteration` on an empty iterable; "
            "guard non-emptiness or pass a default (`next(iter(...), None)`)."
        )
    return None


def _is_guarded_iter_arg(arg: ast.expr, call: ast.Call, context: PythonFileContext) -> bool:
    if isinstance(arg, ast.Call) and len(arg.args) == 1 and not arg.keywords and is_builtin_call(arg, "iter", context):
        return is_provably_nonempty(arg.args[0], call, context)
    return False


def _is_generator_function(
    func: ast.FunctionDef | ast.AsyncFunctionDef,
    cache: dict[ast.AST, bool],
) -> bool:
    if (cached := cache.get(func)) is not None:
        return cached
    stack: list[ast.AST] = list(func.body)
    found = False
    while stack:
        current = stack.pop()
        match current:
            case ast.Yield() | ast.YieldFrom():
                found = True
                break
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef() | ast.Lambda():
                continue
            case _:
                stack.extend(ast.iter_child_nodes(current))
    cache[func] = found
    return found


def _is_infinite_iterator(expr: ast.expr, at: ast.AST, context: PythonFileContext) -> bool:
    if _is_infinite_itertools_call(expr, context):
        return True
    if isinstance(expr, ast.Name):
        binding = context.static_resource_provenance.binding(expr.id, at)
        if binding is not None:
            parent = context.parents.get(binding)
            if isinstance(parent, ast.Assign) and len(parent.targets) == 1 and parent.targets[0] is binding:
                return _is_infinite_itertools_call(parent.value, context)
            if isinstance(parent, ast.AnnAssign) and parent.target is binding and parent.value is not None:
                return _is_infinite_itertools_call(parent.value, context)
    return False


def _is_infinite_itertools_call(expr: ast.expr, context: PythonFileContext) -> bool:
    if not isinstance(expr, ast.Call):
        return False
    symbol = context.imports.resolved_symbol(expr.func, sources=_ITERTOOLS_SOURCES)
    if symbol == "count":
        return True
    if symbol == "cycle":
        return True
    if symbol == "repeat":
        return len(expr.args) == 1 and not any(kw.arg == "times" for kw in expr.keywords)
    return False
