import ast
from typing import TYPE_CHECKING, ClassVar, Final, final, override

from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Fix,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
    TextEdit,
)
from sarj_python_lint.rules._imports import ambiguous_import_names
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_LOGURU: Final = frozenset({"loguru"})
_STREAMS: Final = frozenset({"sys.stdout", "sys.stderr", "sys.__stdout__", "sys.__stderr__"})
_PATHS: Final = frozenset({"pathlib.Path", "pathlib.PurePath"})


@final
class NoLoguruDiagnoseDefault(Rule):
    id = "no-loguru-diagnose-default"
    code = "SARJ847"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="A Loguru sink prints the value of every variable in a traceback unless diagnose is False.",
        rationale=(
            "`logger.add` sets `diagnose=True` by default. Each logged exception then shows the values of the "
            "variables on every line of its traceback, so tokens, names and request bodies reach the log although no "
            "log call mentions them."
        ),
        remediation="Pass `diagnose=False`, or `diagnose=True` for a sink that may show the values.",
        category=RuleCategory.SECURITY,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "Reported sinks are a standard stream, a file path, or any sink with a literal serialize=True. A filter that drops exceptions, or a function sink that ignores the text, is reported too.",
            "A sink held in a variable, `logger.configure(handlers=...)` and stored logger aliases are not traced.",
            "Calls with `**options` or a format that may be a function are not reported, because either can leave the exception out.",
            "An environment that sets LOGURU_DIAGNOSE=NO already has the safe default, which this rule cannot see.",
            "Tests and generated files are not checked. A call whose arguments end in a comment or a closing parenthesis is reported without a fix.",
        ),
        examples={
            "default-diagnose": RuleExample(
                title="The stream shows variable values",
                outcome=ExampleOutcome.MATCH,
                files={"app/logs.py": 'import sys\nfrom loguru import logger\nlogger.add(sys.stderr, level="INFO")\n'},
                fixed_files={
                    "app/logs.py": (
                        'import sys\nfrom loguru import logger\nlogger.add(sys.stderr, level="INFO", diagnose=False)\n'
                    )
                },
                focus_path="app/logs.py",
                expected_count=1,
                public=True,
            ),
            "diagnose-off": RuleExample(
                title="The sink leaves the values out",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/logs.py": "import sys\nfrom loguru import logger\nlogger.add(sys.stderr, diagnose=False)\n"
                },
                focus_path="app/logs.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            "loguru" not in context.symbol_source
            or context.tree is None
            or context.generated
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        shadowed = ambiguous_import_names(context)
        if "*" in shadowed:
            return []
        return [
            Diagnostic(
                path=context.path,
                line=call.lineno,
                col=call.col_offset + 1,
                code=self.code,
                message="This Loguru sink prints the value of every variable in a traceback; pass diagnose=False.",
                severity=Severity.WARNING,
                fixes=_fixes(call, context),
            )
            for call in context.nodes(ast.Call)
            if _adds_loguru_sink(call, context, shadowed)
            and _prints_exceptions(call, context)
            and not context.suppressions.is_suppressed(call.lineno, self.code)
        ]


def _adds_loguru_sink(call: ast.Call, context: PythonFileContext, shadowed: frozenset[str]) -> bool:
    if not isinstance(call.func, ast.Attribute) or call.func.attr != "add":
        return False
    receiver = call.func.value
    root = receiver
    while isinstance(root, ast.Attribute):
        root = root.value
    if isinstance(root, ast.Name) and root.id in shadowed:
        return False
    return context.imports.resolves(receiver, sources=_LOGURU, symbol="logger")


def _prints_exceptions(call: ast.Call, context: PythonFileContext) -> bool:
    options = {keyword.arg: keyword.value for keyword in call.keywords}
    if None in options or "diagnose" in options or ("format" in options and not _is_text(options["format"], context)):
        return False
    match options.get("serialize"):
        case ast.Constant(value=True):
            return True
        case _:
            pass
    sink = call.args[0] if call.args else options.get("sink")
    return sink is not None and _is_stream_or_file(sink, context)


def _is_text(value: ast.expr, context: PythonFileContext) -> bool:
    match value:
        case ast.Constant(value=str()) | ast.JoinedStr():
            return True
        case ast.BinOp(op=ast.Add(), left=left, right=right):
            return _is_text(left, context) and _is_text(right, context)
        case ast.Name(id=name):
            return _holds_only_text(name, context)
        case _:
            return False


def _holds_only_text(name: str, context: PythonFileContext) -> bool:
    text_targets = {
        target
        for node in context.nodes(ast.Assign, ast.AnnAssign)
        if isinstance(node.value, ast.JoinedStr)
        or (isinstance(node.value, ast.Constant) and isinstance(node.value.value, str))
        for target in (node.targets if isinstance(node, ast.Assign) else (node.target,))
    }
    stored = {node for node in context.nodes(ast.Name) if node.id == name and isinstance(node.ctx, ast.Store)}
    return (
        bool(stored)
        and stored <= text_targets
        and all(node.arg != name for node in context.nodes(ast.arg))
        and all((node.asname or node.name) != name for node in context.nodes(ast.alias))
        and all(
            node.name != name
            for node in context.nodes(
                ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.ExceptHandler, ast.MatchAs, ast.MatchStar
            )
        )
    )


def _is_stream_or_file(sink: ast.expr, context: PythonFileContext) -> bool:
    match sink:
        case ast.Constant(value=str()) | ast.JoinedStr() | ast.BinOp(op=ast.Div()):
            return True
        case ast.Call(func=ast.Name(id="str")):
            return context.imports.builtin_is_unshadowed("str")
        case ast.Call(func=func):
            return context.imports.resolved_qualified_name(func) in _PATHS
        case _:
            return context.imports.resolved_qualified_name(sink) in _STREAMS


def _fixes(call: ast.Call, context: PythonFileContext) -> tuple[Fix, ...]:
    values = [*call.args, *(keyword.value for keyword in call.keywords)]
    last = max(values, key=lambda value: (value.end_lineno or 0, value.end_col_offset or 0), default=None)
    if (
        last is None
        or last.end_lineno is None
        or last.end_col_offset is None
        or call.end_lineno is None
        or call.end_col_offset is None
    ):
        return ()
    lines = [line.encode() for line in context.source_lines[last.end_lineno - 1 : call.end_lineno]]
    lines[-1] = lines[-1][: call.end_col_offset - 1]
    lines[0] = lines[0][last.end_col_offset :]
    if b"".join(lines).strip() not in {b"", b","}:
        return ()
    line, col = last.end_lineno, last.end_col_offset + 1
    return (
        Fix(
            "Turn off variable values in tracebacks",
            AutofixPolicy.SAFE,
            python_source_hash(context.source),
            (TextEdit(line, col, line, col, ", diagnose=False"),),
        ),
    )
