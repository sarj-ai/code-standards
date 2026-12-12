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
from sarj_python_lint.rules._nonempty_guards import in_try_except, is_builtin_call, is_provably_nonempty
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_MIN_MAX_NAMES: Final = frozenset({"max", "min"})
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
class NoUnguardedMinMax(Rule):
    id = "no-unguarded-min-max"
    code = "SARJ719"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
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
            "Flags single-positional-argument builtin `min(iterable)` / `max(iterable)` calls without `default=` in production code when `iterable` is a filtered generator expression or an iterable not provably non-empty.",
            "Exempts 2+ positional arguments (`min(a, b)`), explicit `default=` keywords, non-empty literal or module-constant containers, `try ... except ValueError`, and dominating non-emptiness checks (`if xs:`, `if not xs: return/raise`, `if len(xs) > 0:`).",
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
            context.tree is None
            or context.generated
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        if "min(" not in context.source and "max(" not in context.source:
            return []
        return [
            finding
            for call in context.nodes(ast.Call)
            if (finding := _check_min_max_call(call, context, self.code)) is not None
        ]


def _check_min_max_call(call: ast.Call, context: PythonFileContext, code: str) -> Diagnostic | None:
    if len(call.args) != 1 or isinstance(call.args[0], ast.Starred):
        return None
    if not isinstance(call.func, ast.Name) or call.func.id not in _MIN_MAX_NAMES:
        return None
    fn_name = call.func.id
    if not is_builtin_call(call, fn_name, context):
        return None
    if any(kw.arg == "default" or kw.arg is None for kw in call.keywords) or in_try_except(
        call, context, _VALUE_ERROR_EXCEPTIONS
    ):
        return None
    arg = call.args[0]
    if _is_filtered_genexp(arg):
        return Diagnostic(
            path=context.path,
            line=call.lineno,
            col=call.col_offset + 1,
            code=code,
            severity=Severity.WARNING,
            message=(
                f"`{fn_name}()` on a filtered generator expression without `default=` raises `ValueError` "
                "when no item matches; pass `default=...`."
            ),
        )
    if is_provably_nonempty(arg, call, context):
        return None
    return Diagnostic(
        path=context.path,
        line=call.lineno,
        col=call.col_offset + 1,
        code=code,
        severity=Severity.WARNING,
        message=(
            f"`{fn_name}()` on a potentially empty iterable without `default=` raises `ValueError`; "
            "pass `default=...` or guard non-emptiness."
        ),
    )


def _is_filtered_genexp(expr: ast.expr) -> bool:
    return isinstance(expr, ast.GeneratorExp) and any(gen.ifs for gen in expr.generators)
