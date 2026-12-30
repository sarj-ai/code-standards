import ast
from dataclasses import dataclass
import io
import tokenize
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
from sarj_python_lint.rules._class_match_edits import (
    ClassMatchEdit,
    comment_lines,
    edit_is_safe,
    lines_inside_strings,
    written,
)


if TYPE_CHECKING:
    from collections.abc import Sequence

    from sarj_python_lint._file_context import PythonFileContext


_TWO_ARMS: Final = 2
_MIN_OR_PATTERNS: Final = 2
_PATH: Final = "dispatcher.py"
_HEAD: Final = """\
from app.adapters import FallbackAdapter, wire_marker


def attach(adapter: object) -> None:
"""
_MATCHED: Final = f"""\
{_HEAD}    match adapter:
        case FallbackAdapter():
            wire_marker(adapter)
        case _:
            pass
"""
_IF_CHECK: Final = f"""\
{_HEAD}    if isinstance(adapter, FallbackAdapter):
        wire_marker(adapter)
"""
_MULTI_ARM: Final = f"""\
{_HEAD}    match adapter:
        case FallbackAdapter():
            wire_marker(adapter)
        case str():
            return
"""


@final
class NoSingleArmClassMatch(Rule):
    id = "no-single-arm-class-match"
    code = "SARJ808"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Use `if isinstance(...)` instead of a single-arm class `match` with no fallback.",
        rationale=(
            "A `match` with one plain class arm and `case _: pass` checks a single type condition without "
            "exhaustiveness checking or destructuring. It costs three extra lines and one "
            "indentation level compared to `if isinstance(...)`."
        ),
        remediation=(
            "Replace the `match` with `if isinstance(subject, ClassName):` (joining any guard with `and`). "
            "When the subject is a walrus expression, assign it on the line above first. Keep `match` when "
            "there are two or more real arms, subpatterns, or an `as` capture."
        ),
        category=RuleCategory.STYLE,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            (
                "Reports a `match` with one plain class arm (or an OR of plain class arms) without subpatterns "
                "or `as` captures, followed by an unguarded `case _: pass`."
            ),
            (
                "Silent without a `case _:` arm. The type checker then proves that the arm covers every value, reports "
                "an `isinstance` there as unnecessary, and reports the `match` when the type gains a member."
            ),
            (
                "Silent when a second arm names a class, literal or guarded wildcard, when `case _:` executes "
                "anything other than `pass`, or when the arm binds a name or destructures attributes."
            ),
            (
                "The suggested edit is offered only when the subject is a simple name, attribute chain, or "
                "walrus assignment, the arm body starts on its own line without a leading function or class "
                "definition, and no comment sits on the `match`, `case`, or `case _: pass` lines."
            ),
            (
                "The edit is applied when `isinstance` is the builtin, the arm has no guard and names one class or only "
                "builtin ones, a `case _:` exists, a fallback does not affect the statement after it, and "
                "BasedPyright has no accepted errors for the file, which it matches by column. Without a `case _:`, or "
                "with a guard, the class may cover the whole type of the subject, and the type checker then rejects "
                "the `isinstance` call. It stays a suggestion next to another check of the same subject (SARJ080), "
                "where Ruff or another rule would then report the new code (SIM102, SIM103, SIM110, PLR5501, PERF401, "
                "PLR1711, RET503, TRY004, TRY300, SARJ032, SARJ430, SARJ520, SARJ592, SARJ598, SARJ615), and where a comment follows the last arm "
                "at a deeper indentation."
            ),
        ),
        examples={
            "single-arm-wildcard-match": RuleExample(
                title="A single class arm followed by `case _: pass`",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _MATCHED},
                fixed_files={_PATH: _IF_CHECK},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "plain-isinstance-if": RuleExample(
                title="A direct `isinstance` check",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _IF_CHECK},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
            "two-real-arms": RuleExample(
                title="A two-arm type dispatch stays a `match`",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _MULTI_ARM},
                focus_path=_PATH,
                expected_count=0,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.path.suffix == ".pyi" or context.generated or context.tree is None:
            return []
        diagnostics: list[Diagnostic] = []
        for statement in context.nodes(ast.Match):
            classes = _single_class_arm(statement)
            if classes is None:
                continue
            class_expr = " | ".join(ast.unparse(cls) for cls in classes)
            diagnostics.append(
                Diagnostic(
                    path=context.path,
                    line=statement.lineno,
                    col=statement.col_offset + 1,
                    code=self.code,
                    message=(
                        f"This `match` only checks `{class_expr}` with no fallback; "
                        f"use `if isinstance(..., {class_expr}):` instead"
                    ),
                    severity=Severity.WARNING,
                    fixes=_build_fix(statement, class_expr, context),
                )
            )
        return diagnostics


@dataclass(frozen=True, slots=True)
class _SubjectParts:
    expr: str
    walrus_rhs: str | None


@dataclass(frozen=True, slots=True)
class _DedentedBody:
    margin: str
    lines: tuple[str, ...]


def _single_class_arm(statement: ast.Match) -> tuple[ast.expr, ...] | None:
    if len(statement.cases) == _TWO_ARMS and _is_noop_wildcard(statement.cases[1]):
        return _plain_class_targets(statement.cases[0].pattern)
    return None


def _is_noop_wildcard(case: ast.match_case) -> bool:
    return (
        isinstance(case.pattern, ast.MatchAs)
        and case.pattern.pattern is None
        and case.pattern.name is None
        and case.guard is None
        and len(case.body) == 1
        and isinstance(case.body[0], ast.Pass)
    )


def _plain_class_targets(pattern: ast.pattern) -> tuple[ast.expr, ...] | None:
    match pattern:
        case ast.MatchClass():
            if not pattern.patterns and not pattern.kwd_attrs and not pattern.kwd_patterns:
                return (pattern.cls,)
            return None
        case ast.MatchOr() if len(pattern.patterns) >= _MIN_OR_PATTERNS:
            classes: list[ast.expr] = []
            for alt in pattern.patterns:
                if not isinstance(alt, ast.MatchClass) or alt.patterns or alt.kwd_attrs or alt.kwd_patterns:
                    return None
                classes.append(alt.cls)
            return tuple(classes)
        case _:
            return None


def _build_fix(statement: ast.Match, class_expr: str, context: PythonFileContext) -> tuple[Fix, ...]:
    end = statement.end_lineno
    arm = statement.cases[0]
    first_stmt = arm.body[0]
    body_end = arm.body[-1].end_lineno
    if (
        end is None
        or body_end is None
        or not _has_fixable_header(arm, first_stmt)
        or (subject_parts := _subject_parts(statement.subject, context.source)) is None
    ):
        return ()

    comments = comment_lines(context.source)
    if not comments.isdisjoint(range(statement.lineno, first_stmt.lineno)) or not comments.isdisjoint(
        range(body_end + 1, end + 1)
    ):
        return ()

    source_lines = io.StringIO(context.source, newline="").readlines()
    if (body_result := _dedent_arm_body(source_lines, statement, context.source, body_end=body_end, end=end)) is None:
        return ()

    newline = "\r\n" if source_lines[statement.lineno - 1].endswith("\r\n") else "\n"
    guard = None if arm.guard is None else _format_guard(arm.guard, context.source)
    header = _format_header(body_result.margin, subject_parts, class_expr, guard, newline)
    safe = edit_is_safe(ClassMatchEdit(statement, header, arm.body), context)
    return (
        Fix(
            "Replace single-arm class match with `if isinstance(...)`",
            AutofixPolicy.SAFE if safe else AutofixPolicy.SUGGESTION,
            python_source_hash(context.source),
            (TextEdit(statement.lineno, 1, end + 1, 1, header + "".join(body_result.lines)),),
        ),
    )


def _has_fixable_header(arm: ast.match_case, first_stmt: ast.stmt) -> bool:
    header_end = arm.guard.end_lineno if arm.guard is not None else arm.pattern.end_lineno
    return (
        header_end is not None
        and first_stmt.lineno > header_end
        and not isinstance(first_stmt, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
    )


def _subject_parts(subject: ast.expr, source: str) -> _SubjectParts | None:
    if isinstance(subject, ast.NamedExpr):
        if isinstance(subject.value, ast.NamedExpr):
            return None
        return _SubjectParts(subject.target.id, written(subject.value, source))
    current: ast.expr = subject
    while isinstance(current, ast.Attribute):
        current = current.value
    if isinstance(current, ast.Name):
        return _SubjectParts(ast.unparse(subject), None)
    return None


def _dedent_arm_body(
    source_lines: Sequence[str],
    statement: ast.Match,
    source: str,
    *,
    body_end: int,
    end: int,
) -> _DedentedBody | None:
    if (
        not source_lines[end - 1].endswith("\n")
        or source_lines[body_end - 1].rstrip("\r\n").endswith("\\")
        or (case_lineno := _case_lineno(statement, source_lines)) is None
    ):
        return None
    first_stmt = statement.cases[0].body[0]
    margin = source_lines[statement.lineno - 1][: statement.col_offset]
    case_indent = _indentation(source_lines[case_lineno - 1])
    body_indent = source_lines[first_stmt.lineno - 1][: first_stmt.col_offset]
    if not _valid_indentation(margin, case_indent, body_indent):
        return None

    inside_strings = lines_inside_strings(source)
    dedented: list[str] = []
    for line_no, line in enumerate(source_lines[first_stmt.lineno - 1 : body_end], start=first_stmt.lineno):
        if line_no in inside_strings or not line.strip():
            dedented.append(line)
        elif line.startswith(body_indent):
            dedented.append(case_indent + line.removeprefix(body_indent))
        else:
            return None
    return _DedentedBody(margin, tuple(dedented))


def _case_lineno(statement: ast.Match, source_lines: Sequence[str]) -> int | None:
    subject_end_line = statement.subject.end_lineno
    subject_end_col = statement.subject.end_col_offset
    pattern_line = statement.cases[0].pattern.lineno
    if subject_end_line is None or subject_end_col is None:
        return None
    subject_end_char = len(source_lines[subject_end_line - 1].encode("utf-8")[:subject_end_col].decode("utf-8"))
    snippet = "".join(source_lines[statement.lineno - 1 : pattern_line])
    offset = statement.lineno - 1
    seen_colon = False
    for token in tokenize.generate_tokens(io.StringIO(snippet).readline):
        abs_line = token.start[0] + offset
        if not seen_colon:
            if (abs_line, token.start[1]) >= (subject_end_line, subject_end_char) and token.string == ":":
                seen_colon = True
            continue
        if token.type == tokenize.NAME and token.string == "case":
            return abs_line
    return None


def _indentation(line: str) -> str:
    return line[: len(line) - len(line.lstrip())]


def _valid_indentation(margin: str, case_indent: str, body_indent: str) -> bool:
    if margin.strip() or body_indent.strip():
        return False
    return (
        case_indent.startswith(margin)
        and len(case_indent) > len(margin)
        and body_indent.startswith(case_indent)
        and len(body_indent) > len(case_indent)
    )


def _format_header(
    margin: str,
    subject_parts: _SubjectParts,
    class_expr: str,
    guard: str | None,
    newline: str,
) -> str:
    prefix = (
        f"{margin}{subject_parts.expr} = {subject_parts.walrus_rhs}{newline}"
        if subject_parts.walrus_rhs is not None
        else ""
    )
    condition = f"isinstance({subject_parts.expr}, {class_expr})"
    if guard is not None:
        condition = f"{condition} and {guard}"
    return f"{prefix}{margin}if {condition}:{newline}"


def _format_guard(guard: ast.expr, source: str) -> str:
    rendered = written(guard, source)
    match guard:
        case ast.BoolOp(op=ast.Or()) | ast.IfExp() | ast.Lambda() | ast.NamedExpr() | ast.Yield() | ast.YieldFrom():
            return f"({rendered})"
        case _:
            return rendered
