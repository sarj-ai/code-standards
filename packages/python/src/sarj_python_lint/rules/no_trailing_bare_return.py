import ast
from dataclasses import dataclass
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
from sarj_python_lint.rules._ast_index import children
from sarj_python_lint.rules._trailing_return_folds import closing_blocks, folds_without_return


if TYPE_CHECKING:
    from collections.abc import Sequence

    from sarj_python_lint._file_context import PythonFileContext


type _Function = ast.FunctionDef | ast.AsyncFunctionDef

_MESSAGE: Final = "The function ends after this block anyway; delete the bare return."
_OTHER_SCOPES: Final = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)
_PATH: Final = "app/notify.py"
_NOTIFY: Final = """\
def notify(user: str, outbox: list[str]) -> None:
    try:
        outbox.append(user)
{ending}    except ValueError:
        outbox.clear()
"""
_TRAILING: Final = _NOTIFY.format(ending="        return\n")
_PLAIN: Final = _NOTIFY.format(ending="")
_EARLY: Final = """\
def notify(user: str, outbox: list[str]) -> None:
    if not user:
        outbox.clear()
        return
    outbox.append(user)
"""


@final
class NoTrailingBareReturn(Rule):
    id = "no-trailing-bare-return"
    code = "SARJ814"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Delete a bare return at the end of a block after which the function ends anyway.",
        rationale=(
            "A bare `return` that closes the last `if`, `with` or `try` of a function says what happens without "
            "it: the function ends and returns `None`. A reader who meets it looks for the code it skips, and "
            "finds none."
        ),
        remediation=(
            "Delete the `return`. Keep it where code follows the block, in a loop, and in a `try` body whose "
            "`else` block would otherwise run."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            (
                "Reports a bare `return` that is the last of two or more statements in a block, when that block is "
                "a branch of an `if`, the body of a `with`, or the body, an `except` handler or the `else` of a "
                "`try`, and that statement is the last one of the function body or of another such block. The "
                "body of a `try` that has an `else` is not such a block. The `return` stands alone on its line "
                "and only blank lines separate it from the statement before."
            ),
            (
                "Stays silent in a function that returns a value anywhere, for `return None`, for a `return` "
                "that is the only statement of its block, shares its line with a comment or another statement, "
                "follows a comment line or a line that ends in a backslash, and for a `return` directly in the function "
                "body, which Ruff's `useless-return` (PLR1711) reports. Blocks of `for`, `while`, `match`, `finally` and "
                "`try`/`except*` are never looked into: in a loop a `return` leaves the loop, and in `finally` "
                "it hides an exception."
            ),
            (
                "Safe autofix deletes the line of the `return` and the blank lines directly above it. A `return` "
                "that only another deleted `return` kept from being the last statement is reported on the next run."
            ),
            (
                "The fix is withheld where Ruff could then ask to fold or simplify what is left: a lone `pass`, an `if` "
                "or `with` that is alone in another one, an `if` alone in an `else`, one simple statement in a `try` "
                "whose handler only passes, a lone assignment in both arms of an `if`, a lone minimum, maximum, "
                "removal after an `in` test or cut-off prefix or suffix, and an `if` and `elif` that become equal."
            ),
        ),
        examples={
            "return-that-ends-the-last-block": RuleExample(
                title="A bare return at the end of the last try body",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _TRAILING},
                fixed_files={_PATH: _PLAIN},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "return-that-skips-code": RuleExample(
                title="A bare return that skips the rest of the function",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _EARLY},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.generated or context.tree is None:
            return []
        findings: list[Diagnostic] = []
        for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
            if _returns_a_value(function):
                continue
            for closing in closing_blocks(function.body, context.source_lines):
                if (found := _deletable_return(closing.body, context)) is None:
                    continue
                trailing = found.statement
                if context.suppressions.is_suppressed(trailing.lineno, self.code):
                    continue
                fix = Fix(
                    "Delete the bare return",
                    AutofixPolicy.SAFE,
                    python_source_hash(context.source),
                    (TextEdit(found.first_line, 1, trailing.lineno + 1, 1, ""),),
                )
                findings.append(
                    Diagnostic(
                        context.path,
                        trailing.lineno,
                        trailing.col_offset + 1,
                        self.code,
                        _MESSAGE,
                        severity=Severity.WARNING,
                        fixes=() if folds_without_return(closing, context.source_lines) else (fix,),
                    )
                )
        return sorted(findings, key=lambda finding: (finding.line, finding.col))


@dataclass(frozen=True, slots=True)
class _Deletion:
    first_line: int
    statement: ast.Return


def _returns_a_value(function: _Function) -> bool:
    pending: list[ast.AST] = list(function.body)
    while pending:
        node = pending.pop()
        if isinstance(node, ast.Return) and node.value is not None:
            return True
        if not isinstance(node, _OTHER_SCOPES):
            pending += children(node)
    return False


def _deletable_return(block: Sequence[ast.stmt], context: PythonFileContext) -> _Deletion | None:
    match block:
        case [*_, ast.stmt(end_lineno=int(before)), ast.Return(value=None, lineno=line) as trailing]:
            pass
        case _:
            return None
    lines = context.source_lines
    has_line_end = line < len(lines) or context.source.endswith(("\n", "\r"))
    if (
        lines[line - 1].strip() != "return"
        or not has_line_end
        or lines[before - 1].rstrip().endswith("\\")
        or any(text.strip() for text in lines[before : line - 1])
    ):
        return None
    return _Deletion(before + 1, trailing)
