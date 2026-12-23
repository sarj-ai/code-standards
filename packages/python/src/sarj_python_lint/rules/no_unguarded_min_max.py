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
from sarj_python_lint.rules._ast_index import NodeIndex, walk as walk_ast
from sarj_python_lint.rules._nonempty_guards import in_try_except, is_builtin_call, is_provably_nonempty
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_MIN_MAX_NAMES: Final = frozenset({"max", "min"})
_MIN_MAX_CALL_RE: Final = re.compile(r"(?<![.\w])(?:min|max)\s*\(")
_VALUE_ERROR_EXCEPTIONS: Final = frozenset({"Exception", "ValueError"})

_BAD_EXAMPLE = """\
def earliest_active_deadline(tasks: list[dict[str, int]]) -> int:
    return min(task["deadline"] for task in tasks if task["active"])
"""

_GOOD_EXAMPLE = """\
def earliest_active_deadline(tasks: list[dict[str, int]]) -> int | None:
    return min((task["deadline"] for task in tasks if task["active"]), default=None)
"""


@final
class NoUnguardedMinMax(ProjectRule):
    id = "no-unguarded-min-max"
    code = "SARJ719"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Provide a default or prove non-emptiness before calling single-iterable min() or max().",
        rationale=(
            "Calling `min(iterable)` or `max(iterable)` without `default=` raises `ValueError` whenever the "
            "iterable is empty — especially on filtered generator expressions or unguarded runtime collections."
        ),
        remediation=(
            "Pass `default=...` (for example `min(..., default=None)`), or guard non-emptiness (`if items:`) "
            "or catch `ValueError` before calling `min()` / `max()`."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Flags single-positional-argument builtin `min(iterable)` / `max(iterable)` calls without `default=` in production code when `iterable` is a filtered generator expression or comprehension, or an iterable not provably non-empty.",
            "Exempts 2+ positional arguments (`min(a, b)`), explicit `default=` keywords, non-empty literals/constants/enums, `try ... except ValueError`, dominating non-emptiness checks (including walrus guards `if xs := ...:` and sequence unpacking `first, *rest = xs`), `range(len(xs))` over non-empty iterables, explicit-separator `str.split(sep)` / `rsplit(sep)`, non-`None`-guaranteed filtered comprehensions, `itertools.chain` with a non-empty argument, and same-module unconditionally non-empty helpers; rebinding or shrinking mutations invalidate prior guards.",
            "Test files, test-support modules, and generated files are excluded.",
        ),
        examples={
            "unguarded-filtered-min": RuleExample(
                title="Calling min() on a filtered generator expression without default= raises ValueError when empty",
                outcome=ExampleOutcome.MATCH,
                files={"app/scheduler.py": _BAD_EXAMPLE},
                focus_path="app/scheduler.py",
                expected_count=1,
                public=True,
            ),
            "total-min-with-default": RuleExample(
                title="Pass default=None to handle empty iterables totally",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/scheduler.py": _GOOD_EXAMPLE},
                focus_path="app/scheduler.py",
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
            or _MIN_MAX_CALL_RE.search(context.symbol_source) is None
            or context.generated
            or (tree := context.tree) is None
        ):
            return []
        return [
            finding
            for call in _candidate_min_max_calls(context, tree)
            if (finding := _check_min_max_call(call, context, self.code)) is not None
        ]


def _candidate_min_max_calls(context: PythonFileContext, tree: ast.Module) -> list[ast.Call]:
    calls = (
        context.nodes(ast.Call)
        if NodeIndex.shared(tree) is not None
        else (node for node in walk_ast(tree) if isinstance(node, ast.Call))
    )
    return [
        call
        for call in calls
        if len(call.args) == 1
        and not isinstance(call.args[0], ast.Starred)
        and isinstance(call.func, ast.Name)
        and call.func.id in _MIN_MAX_NAMES
        and not any(kw.arg == "default" or kw.arg is None for kw in call.keywords)
    ]


def _check_min_max_call(call: ast.Call, context: PythonFileContext, code: str) -> Diagnostic | None:
    if not isinstance(call.func, ast.Name):
        return None
    arg = call.args[0]
    if (
        _is_trivial_nonempty_literal(arg)
        or in_try_except(call, context, _VALUE_ERROR_EXCEPTIONS)
        or is_provably_nonempty(arg, call, context)
    ):
        return None
    fn_name = call.func.id
    if not is_builtin_call(call, fn_name, context):
        return None
    if _is_filtered_genexp(arg):
        message = (
            f"`{fn_name}()` on a filtered generator expression without `default=` raises `ValueError` "
            "when no item matches; pass `default=...`."
        )
    elif _is_filtered_comp(arg):
        message = (
            f"`{fn_name}()` on a filtered comprehension without `default=` raises `ValueError` "
            "when no item matches; pass `default=...`."
        )
    else:
        message = (
            f"`{fn_name}()` on a potentially empty iterable without `default=` raises `ValueError`; "
            "pass `default=...` or guard non-emptiness."
        )
    return Diagnostic(
        path=context.path,
        line=call.lineno,
        col=call.col_offset + 1,
        code=code,
        severity=Severity.ERROR,
        message=message,
    )


def _is_trivial_nonempty_literal(expr: ast.expr) -> bool:
    match expr:
        case ast.List(elts=elts) | ast.Tuple(elts=elts) | ast.Set(elts=elts):
            return any(not isinstance(elt, ast.Starred) for elt in elts)
        case ast.Dict(keys=keys):
            return any(key is not None for key in keys)
        case ast.Constant(value=(str() | bytes()) as value):
            return bool(value)
        case _:
            return False


def _is_filtered_genexp(expr: ast.expr) -> bool:
    return isinstance(expr, ast.GeneratorExp) and any(gen.ifs for gen in expr.generators)


def _is_filtered_comp(expr: ast.expr) -> bool:
    return isinstance(expr, ast.ListComp | ast.SetComp | ast.DictComp) and any(gen.ifs for gen in expr.generators)
