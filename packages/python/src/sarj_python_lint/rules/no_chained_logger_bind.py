from __future__ import annotations

import ast
import re
from typing import TYPE_CHECKING, Final, final, override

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
from sarj_python_lint.rules._logging import LOG_METHODS
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._suppression_comments import scan_comments_or_none


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex


_STRUCTURED: Final = (
    ast.List,
    ast.Dict,
    ast.Set,
    ast.Tuple,
    ast.ListComp,
    ast.DictComp,
    ast.SetComp,
    ast.GeneratorExp,
    ast.Starred,
)
_LOGURU_LOGGER: Final = "loguru.logger"
_PLAIN_LITERAL: Final = re.compile(r"""(["'])(?:(?!\1)[^\\\n]|\\.)*\1""")
_MESSAGE = (
    "This `logger.bind(...)` is chained into a single log call, so its values appear only as structured extras. "
    "Put the values in the message with `{}` placeholders, or keep the bound logger in a variable and reuse it."
)
_REJECTED = """\
from loguru import logger


def report(sent: int, failed: int) -> None:
    logger.bind(sent=sent, failed=failed).info("batch finished")
"""
_ACCEPTED = """\
from loguru import logger


def report(sent: int, failed: int) -> None:
    logger.info("batch finished: {} sent, {} failed", sent, failed)
"""


@final
class NoChainedLoggerBind(Rule):
    id = "no-chained-logger-bind"
    code = "SARJ662"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Put values in the loguru message instead of binding them for one log call.",
        rationale=(
            "Values attached with `logger.bind(...)` for a single call are visible only to sinks that print "
            "extras. A plain-text sink, an incident search on the message or a copied log line shows the sentence "
            "without the counts or identifiers that explain it. Binding earns its keep when the bound logger is "
            "reused for several calls."
        ),
        remediation=(
            "Write the values into the message with `{}` placeholders. If several calls share the same context, "
            "assign the bound logger to a variable and reuse it, or use `logger.contextualize`."
        ),
        category=RuleCategory.STYLE,
        autofix=AutofixPolicy.SUGGESTION,
        limitations=(
            (
                "Checks `logger.bind(...).<level>(...)` (not the generic `log` method) where `logger` is imported from loguru, the bind call has "
                "only scalar keyword values and at least one is not a constant, and the log message is a literal with no `{}` placeholder."
            ),
            "Bound loggers kept in variables, `**` unpacking, list, dict and comprehension literals, bind calls whose values are all constants (the sink-routing idiom, such as `bind(audit=True)`), and messages that already use placeholders are accepted. A name that holds a list, or `dict(...)`, is not recognized as structured. `bind().bind()` and `opt().bind()` chains are not followed.",
            "The suggested edit names each non-constant value in the message and passes every bound value as a keyword, so the structured extras stay the same. It is not applied automatically, because a value masked by its field name in the extras becomes plain message text. Calls with comments, extra positional arguments, `**` unpacking, repeated names, a closing brace or a message that is not one plain string literal get no edit.",
            "Tests and generated files are excluded.",
        ),
        examples={
            "bind-for-one-call": RuleExample(
                title="Values are bound for a single log call",
                outcome=ExampleOutcome.MATCH,
                files={"jobs/report.py": _REJECTED},
                focus_path="jobs/report.py",
                expected_count=1,
                public=True,
            ),
            "values-in-message": RuleExample(
                title="Values are part of the message",
                outcome=ExampleOutcome.NO_MATCH,
                files={"jobs/report.py": _ACCEPTED},
                focus_path="jobs/report.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            "bind" not in context.symbol_source
            or context.tree is None
            or context.generated
            or is_test_path(context.path)
        ):
            return []
        imports = context.imports
        return [
            Diagnostic(
                context.path,
                call.lineno,
                call.col_offset + 1,
                self.code,
                _MESSAGE,
                severity=Severity.ERROR,
                fixes=_message_fix(call, context),
            )
            for call in context.nodes(ast.Call)
            if _chained_bind(call, imports) and not context.suppressions.is_suppressed(call.lineno, self.code)
        ]


def _chained_bind(call: ast.Call, imports: ImportIndex) -> bool:
    match call:
        case ast.Call(
            func=ast.Attribute(
                attr=level, value=ast.Call(func=ast.Attribute(attr="bind", value=root), args=[], keywords=fields)
            ),
            args=[ast.Constant(value=str() as message), *_],
        ) if (
            level in LOG_METHODS
            and level != "log"
            and fields
            and all(item.arg is not None and _scalar(item.value) for item in fields)
            and any(not isinstance(item.value, ast.Constant) for item in fields)
            and "{" not in message
        ):
            return imports.resolved_qualified_name(root) == _LOGURU_LOGGER
        case _:
            return False


def _scalar(value: ast.expr) -> bool:
    return not isinstance(value, _STRUCTURED)


def _message_fix(call: ast.Call, context: PythonFileContext) -> tuple[Fix, ...]:
    comments = scan_comments_or_none(context.source)
    end_line = call.end_lineno or call.lineno
    if (
        comments is None
        or any(call.lineno <= comment.line <= end_line for comment in comments)
        or (replacement := _message_call(call, context.source)) is None
    ):
        return ()
    edit = TextEdit(call.lineno, call.col_offset + 1, end_line, (call.end_col_offset or 0) + 1, replacement)
    return (
        Fix(
            "Put the bound values in the message",
            AutofixPolicy.SUGGESTION,
            python_source_hash(context.source),
            (edit,),
        ),
    )


def _message_call(call: ast.Call, source: str) -> str | None:
    match call:
        case ast.Call(
            func=ast.Attribute(attr=level, value=ast.Call(func=ast.Attribute(value=root), keywords=bound)),
            args=[ast.Constant(value=str() as message) as template],
            keywords=fields,
        ) if "}" not in message:
            pass
        case _:
            return None
    names = {item.arg for item in (*bound, *fields)}
    receiver, literal, *arguments = (
        ast.get_source_segment(source, node) or "" for node in (root, template, *bound, *fields)
    )
    if None in names or len(names) != len(arguments) or _PLAIN_LITERAL.fullmatch(literal) is None:
        return None
    values = ", ".join(f"{item.arg}={{{item.arg}}}" for item in bound if not isinstance(item.value, ast.Constant))
    separator = ": " if message[-1:].isalnum() else " "
    text = f"{literal[:-1]}{separator}{values}{literal[-1]}"
    return f"{receiver}.{level}({', '.join((text, *arguments))})"
