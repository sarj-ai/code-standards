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
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex


_POLICIES: Final = frozenset(
    {"tenacity.retry", "tenacity.Retrying", "tenacity.AsyncRetrying", "tenacity.asyncio.AsyncRetrying"}
)
_NO_STOP: Final = frozenset({"tenacity.stop_never", "tenacity.stop.stop_never"})
_RETRY_ERROR: Final = "RetryError"
_RESULT_CONDITIONS: Final = frozenset({"retry_if_result", "retry_if_not_result"})
_COMBINED_CONDITIONS: Final = frozenset({"retry_any", "retry_all"})
_CHOSEN_ENDINGS: Final = frozenset({"reraise", "retry_error_callback", "retry_error_cls"})
_DERIVING_METHODS: Final = frozenset({"copy", "retry_with"})
_PATH: Final = "app/bank_client.py"
_BODY: Final = """\
import httpx
from tenacity import AsyncRetrying, retry_if_exception_type, stop_after_attempt


async def read_balance(client: httpx.AsyncClient) -> float | None:
    policy = AsyncRetrying({options})
    try:
        response = await policy(client.get, "/balance")
    except httpx.TransportError:
        return None
    return float(response.text)
"""
_OPTIONS: Final = "stop=stop_after_attempt(3), retry=retry_if_exception_type(httpx.TransportError)"


@final
class RequireTenacityReraise(Rule):
    id = "require-tenacity-reraise"
    code = "SARJ877"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Let a tenacity retry policy raise the real error when its attempts run out.",
        rationale=(
            "When `stop=` ends the attempts, tenacity raises its own `RetryError` instead of the last error. A caller "
            "that catches `httpx.TransportError` or a database error then misses the failure it was written for. Logs "
            "and metrics that record the error's type say `RetryError`, and its text lacks the original message."
        ),
        remediation=(
            "Pass `reraise=True`, and change tests that expect `RetryError`. A policy that also repeats on results "
            "still raises `RetryError` when its last attempt returned a value. To keep `RetryError` for errors too, "
            "write `reraise=False`."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only calls to `tenacity.retry`, `Retrying` and `AsyncRetrying` with a `stop=` other than `stop_never` are checked. Positional arguments, `**options`, subclasses and a `stop=` added with `copy()` are left alone.",
            "Left alone: an explicit `reraise=`, `retry_error_callback=` or `retry_error_cls=`, and a policy that repeats only on results, where no error is hidden.",
            "A file that uses `tenacity.RetryError`, or passes one of those three options to `copy()` or `retry_with()`, is left alone. A handler in another file is not seen.",
            "Only top-level imports are followed, and a file that also binds the imported name, such as a parameter called `retry`, is not checked for that name. A retry condition read from a variable is taken as repeating on errors.",
            "Test files, test support and generated files are not checked.",
        ),
        examples={
            "hidden-transport-error": RuleExample(
                title="The handler never sees the transport error",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BODY.format(options=_OPTIONS)},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "reraised-transport-error": RuleExample(
                title="The last error reaches the handler",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _BODY.format(options=f"{_OPTIONS}, reraise=True")},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        if (
            "tenacity" not in context.symbol_source
            or is_test_path(path)
            or is_test_support_path(path)
            or context.generated
            or context.tree is None
        ):
            return []
        findings = [
            Diagnostic(
                path=path,
                line=call.lineno,
                col=call.col_offset + 1,
                code=self.code,
                message=(
                    "When `stop=` ends this tenacity policy it raises `RetryError`, so callers that catch the real "
                    "error miss it; pass `reraise=True`."
                ),
                severity=Severity.WARNING,
            )
            for call in context.nodes(ast.Call)
            if _hides_last_error(call, context) and not context.suppressions.is_suppressed(call.lineno, self.code)
        ]
        if not findings or _expects_another_ending(context):
            return []
        return sorted(findings, key=lambda finding: (finding.line, finding.col))


def _hides_last_error(call: ast.Call, context: PythonFileContext) -> bool:
    imports = context.imports
    options = {keyword.arg: keyword.value for keyword in call.keywords}
    if (
        call.args
        or "stop" not in options
        or not (_CHOSEN_ENDINGS | {None}).isdisjoint(options)
        or imports.resolved_qualified_name(call.func) not in _POLICIES
        or imports.resolved_qualified_name(options["stop"]) in _NO_STOP
    ):
        return False
    condition = options.get("retry")
    return condition is None or not _repeats_only_on_results(condition, imports)


def _repeats_only_on_results(condition: ast.expr, imports: ImportIndex) -> bool:
    pending = [condition]
    while pending:
        match pending.pop():
            case ast.BinOp(left=left, op=ast.BitOr() | ast.BitAnd(), right=right):
                pending += (left, right)
            case ast.Call(func=func, args=args):
                name = (imports.resolved_qualified_name(func) or "").rpartition(".")[2]
                if name in _COMBINED_CONDITIONS:
                    pending += args
                elif name not in _RESULT_CONDITIONS:
                    return False
            case _:
                return False
    return True


def _expects_another_ending(context: PythonFileContext) -> bool:
    return any(
        _names_retry_error(node, context.imports) for node in context.nodes(ast.ImportFrom, ast.Attribute)
    ) or any(
        isinstance(call.func, ast.Attribute)
        and call.func.attr in _DERIVING_METHODS
        and any(keyword.arg in _CHOSEN_ENDINGS for keyword in call.keywords)
        for call in context.nodes(ast.Call)
    )


def _names_retry_error(node: ast.ImportFrom | ast.Attribute, imports: ImportIndex) -> bool:
    match node:
        case ast.ImportFrom(module="tenacity", names=names):
            return any(name.name == _RETRY_ERROR for name in names)
        case ast.Attribute(attr="RetryError"):
            return imports.resolved_qualified_name(node) == f"tenacity.{_RETRY_ERROR}"
        case _:
            return False
