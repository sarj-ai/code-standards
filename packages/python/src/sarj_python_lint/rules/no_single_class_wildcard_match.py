import ast
from dataclasses import dataclass
from enum import StrEnum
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
from sarj_python_lint.rules._ast_index import children
from sarj_python_lint.rules._class_match_edits import (
    ClassMatchEdit,
    comment_lines,
    edit_is_safe,
    lines_inside_strings,
    written,
)
from sarj_python_lint.rules.prefer_match_type_dispatch import body_terminates


if TYPE_CHECKING:
    from collections.abc import Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex


_TWO_ARMS: Final = 2
_MIN_OR_PATTERNS: Final = 2
_TYPING_SOURCES: Final = frozenset({"typing", "typing_extensions"})
_ISINSTANCE_ARGS: Final = 2
_NESTED_SCOPES: Final = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)
_PATH: Final = "dispatcher.py"
_HEAD: Final = """\
from app.adapters import FallbackAdapter


def describe(adapter: object) -> str:
"""
_MATCHED: Final = f"""\
{_HEAD}    match adapter:
        case FallbackAdapter():
            return adapter.name
        case _:
            return "default"
"""
_GUARDED: Final = f"""\
{_HEAD}    if isinstance(adapter, FallbackAdapter):
        return adapter.name
    return "default"
"""
_MULTI_ARM: Final = f"""\
{_HEAD}    match adapter:
        case FallbackAdapter():
            return adapter.name
        case str():
            return adapter
        case _:
            return "default"
"""


class _WildcardShape(StrEnum):
    TERMINATING = "terminating"
    SKIPPED_CLASS = "skipped_class"


@final
class NoSingleClassWildcardMatch(Rule):
    id = "no-single-class-wildcard-match"
    code = "SARJ809"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Use `if isinstance(...)` instead of a single-class `match` with a wildcard fallback.",
        rationale=(
            "A two-arm `match` with one plain class arm that always terminates (or is `pass`) and a wildcard "
            "`case _:` fallback checks a single type condition without exhaustiveness checking or destructuring. "
            "It costs two or three extra lines and one or two indentation levels compared to a flat `if isinstance(...)` "
            "guard."
        ),
        remediation=(
            "Replace the `match` with `if isinstance(subject, ClassName):` (joining any guard with `and`) and place "
            "the wildcard fallback directly after a terminating first arm, or use `if not isinstance(subject, ClassName):` "
            "when the class arm is `pass`. When the subject is a walrus expression, assign it on the line above first. "
            "Keep `match` when there are two or more class arms, subpatterns, or an `as` capture."
        ),
        category=RuleCategory.STYLE,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            (
                "Reports a two-arm `match` whose first arm is a plain class pattern (or OR of plain class patterns) "
                "without subpatterns or `as` captures and whose second arm is an unguarded `case _:` executing "
                "non-`pass` code without `assert_never(...)`, when the first arm always terminates (`return`, `raise`, "
                "`break`, `continue`) or is an unguarded `pass`."
            ),
            (
                "Silent when `case _:` is `pass` (owned by `no-single-arm-class-match`), when the first arm falls "
                "through without terminating, when `case _:` calls `assert_never(...)` or binds a name or guard, "
                "when `case _:` starts with an `isinstance` check on the same subject (prefer adding a second class "
                "arm instead), or when the first arm binds a name or destructures attributes."
            ),
            (
                "The suggested edit is offered only when the subject is a simple name, attribute chain, or walrus "
                "assignment, each kept arm body starts on its own line without a leading function or class definition, "
                "and no comment sits on the `match`, `case`, or dropped `pass` lines."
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
            "single-class-wildcard-match": RuleExample(
                title="A terminating single-class arm with a wildcard fallback",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _MATCHED},
                fixed_files={_PATH: _GUARDED},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "plain-isinstance-guard": RuleExample(
                title="A direct `isinstance` guard followed by the fallback",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _GUARDED},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
            "multi-arm-type-dispatch": RuleExample(
                title="A multi-class type dispatch stays a `match`",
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
            if (matched := _classify_match(statement, context.imports)) is None:
                continue
            diagnostics.append(
                Diagnostic(
                    path=context.path,
                    line=statement.lineno,
                    col=statement.col_offset + 1,
                    code=self.code,
                    message=_format_message(matched.shape, matched.class_expr),
                    severity=Severity.WARNING,
                    fixes=_build_fix(statement, matched, context),
                )
            )
        return diagnostics


@dataclass(frozen=True, slots=True)
class _WildcardMatch:
    shape: _WildcardShape
    class_expr: str


def _format_message(shape: _WildcardShape, class_expr: str) -> str:
    match shape:
        case _WildcardShape.TERMINATING:
            return (
                f"This `match` checks `{class_expr}` with a wildcard fallback; "
                f"use `if isinstance(..., {class_expr}):` instead"
            )
        case _WildcardShape.SKIPPED_CLASS:
            return (
                f"This `match` skips `{class_expr}` and runs only the wildcard fallback; "
                f"use `if not isinstance(..., {class_expr}):` instead"
            )


def _classify_match(statement: ast.Match, imports: ImportIndex) -> _WildcardMatch | None:
    if (
        len(statement.cases) != _TWO_ARMS
        or not _is_wildcard(statement.cases[1])
        or (class_expr := _class_pattern_expr(statement.cases[0].pattern)) is None
    ):
        return None
    arm0, arm1 = statement.cases
    if (
        _is_pass_body(arm1.body)
        or _contains_assert_never(arm1.body, imports)
        or _fallback_checks_same_subject_type(statement.subject, arm1.body)
    ):
        return None
    if body_terminates(arm0.body):
        return _WildcardMatch(_WildcardShape.TERMINATING, class_expr)
    if arm0.guard is None and _is_pass_body(arm0.body):
        return _WildcardMatch(_WildcardShape.SKIPPED_CLASS, class_expr)
    return None


def _is_wildcard(case: ast.match_case) -> bool:
    return (
        isinstance(case.pattern, ast.MatchAs)
        and case.pattern.pattern is None
        and case.pattern.name is None
        and case.guard is None
    )


def _is_pass_body(body: Sequence[ast.stmt]) -> bool:
    return len(body) == 1 and isinstance(body[0], ast.Pass)


def _contains_assert_never(body: Sequence[ast.stmt], imports: ImportIndex) -> bool:
    pending: list[ast.AST] = list(body)
    while pending:
        node = pending.pop()
        if isinstance(node, _NESTED_SCOPES):
            continue
        if isinstance(node, ast.Call):
            if imports.resolves(node.func, sources=_TYPING_SOURCES, symbol="assert_never"):
                return True
            match node.func:
                case ast.Name(id="assert_never") | ast.Attribute(attr="assert_never"):
                    return True
                case _:
                    pass
        pending.extend(children(node))
    return False


def _fallback_checks_same_subject_type(subject: ast.expr, body: Sequence[ast.stmt]) -> bool:
    subject_name = subject.target.id if isinstance(subject, ast.NamedExpr) else ast.unparse(subject)
    for index, stmt in enumerate(body):
        if not isinstance(stmt, ast.If):
            return False
        if _is_same_subject_isinstance(stmt.test, subject_name):
            return True
        if not _is_same_subject_none_check(stmt.test, subject_name):
            return False
        if stmt.orelse:
            return _fallback_checks_same_subject_type(subject, stmt.orelse)
        if not body_terminates(stmt.body) or index + 1 >= len(body):
            return False
    return False


def _is_same_subject_isinstance(test: ast.expr, subject_name: str) -> bool:
    while isinstance(test, ast.BoolOp) and isinstance(test.op, ast.And):
        test = test.values[0]
    if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.Or):
        return any(_is_same_subject_isinstance(value, subject_name) for value in test.values)
    return (
        isinstance(test, ast.Call)
        and isinstance(test.func, ast.Name)
        and test.func.id == "isinstance"
        and len(test.args) == _ISINSTANCE_ARGS
        and ast.unparse(test.args[0]) == subject_name
    )


def _is_same_subject_none_check(test: ast.expr, subject_name: str) -> bool:
    while isinstance(test, ast.BoolOp) and isinstance(test.op, ast.And):
        test = test.values[0]
    if not (isinstance(test, ast.Compare) and len(test.ops) == 1 and isinstance(test.ops[0], ast.Is)):
        return False
    right = test.comparators[0]
    return (isinstance(right, ast.Constant) and right.value is None and ast.unparse(test.left) == subject_name) or (
        isinstance(test.left, ast.Constant) and test.left.value is None and ast.unparse(right) == subject_name
    )


def _class_pattern_expr(pattern: ast.pattern) -> str | None:
    match pattern:
        case ast.MatchClass() if not pattern.patterns and not pattern.kwd_attrs and not pattern.kwd_patterns:
            return ast.unparse(pattern.cls)
        case ast.MatchOr() if len(pattern.patterns) >= _MIN_OR_PATTERNS:
            names: list[str] = []
            for alt in pattern.patterns:
                if not isinstance(alt, ast.MatchClass) or alt.patterns or alt.kwd_attrs or alt.kwd_patterns:
                    return None
                names.append(ast.unparse(alt.cls))
            return " | ".join(names)
        case _:
            return None


def _build_fix(statement: ast.Match, matched: _WildcardMatch, context: PythonFileContext) -> tuple[Fix, ...]:
    end = statement.end_lineno
    if end is None:
        return ()

    source_lines = io.StringIO(context.source, newline="").readlines()
    margin = source_lines[statement.lineno - 1][: statement.col_offset]
    newline = "\r\n" if source_lines[statement.lineno - 1].endswith("\r\n") else "\n"
    if (
        not source_lines[end - 1].endswith("\n")
        or margin.strip()
        or (header := _build_header(statement, matched, margin, newline, context.source)) is None
    ):
        return ()

    comments = comment_lines(context.source)
    inside_strings = lines_inside_strings(context.source)

    match matched.shape:
        case _WildcardShape.TERMINATING:
            replacement = _build_terminating_replacement(
                statement,
                source_lines,
                header=header,
                margin=margin,
                comments=comments,
                inside_strings=inside_strings,
                end=end,
            )
        case _WildcardShape.SKIPPED_CLASS:
            replacement = _build_skipped_class_replacement(
                statement,
                source_lines,
                header=header,
                margin=margin,
                comments=comments,
                inside_strings=inside_strings,
                end=end,
            )

    if replacement is None:
        return ()
    class_arm, fallback = (case.body for case in statement.cases)
    edit = (
        ClassMatchEdit(statement, header, class_arm, fallback)
        if matched.shape is _WildcardShape.TERMINATING
        else ClassMatchEdit(statement, header, fallback)
    )
    return (
        Fix(
            "Replace single-class wildcard match with `if isinstance(...)`",
            AutofixPolicy.SAFE if edit_is_safe(edit, context) else AutofixPolicy.SUGGESTION,
            python_source_hash(context.source),
            (TextEdit(statement.lineno, 1, end + 1, 1, replacement),),
        ),
    )


def _build_header(statement: ast.Match, matched: _WildcardMatch, margin: str, newline: str, source: str) -> str | None:
    subject = statement.subject
    if isinstance(subject, ast.NamedExpr):
        if isinstance(subject.value, ast.NamedExpr):
            return None
        prefix = f"{margin}{subject.target.id} = {written(subject.value, source)}{newline}"
        subject_expr = subject.target.id
    else:
        current: ast.expr = subject
        while isinstance(current, ast.Attribute):
            current = current.value
        if not isinstance(current, ast.Name):
            return None
        prefix = ""
        subject_expr = ast.unparse(subject)

    condition = f"isinstance({subject_expr}, {matched.class_expr})"
    match matched.shape:
        case _WildcardShape.SKIPPED_CLASS:
            condition = f"not {condition}"
        case _WildcardShape.TERMINATING:
            if (guard := statement.cases[0].guard) is not None:
                rendered = written(guard, source)
                match guard:
                    case (
                        ast.BoolOp(op=ast.Or())
                        | ast.IfExp()
                        | ast.Lambda()
                        | ast.NamedExpr()
                        | ast.Yield()
                        | ast.YieldFrom()
                    ):
                        rendered = f"({rendered})"
                    case _:
                        pass
                condition = f"{condition} and {rendered}"
    return f"{prefix}{margin}if {condition}:{newline}"


def _build_terminating_replacement(
    statement: ast.Match,
    source_lines: Sequence[str],
    *,
    header: str,
    margin: str,
    comments: frozenset[int],
    inside_strings: frozenset[int],
    end: int,
) -> str | None:
    arm0, arm1 = statement.cases
    first0, first1 = arm0.body[0], arm1.body[0]
    end0, end1 = arm0.body[-1].end_lineno, arm1.body[-1].end_lineno
    if (
        end0 is None
        or end1 is None
        or not _has_fixable_header(arm0, first0)
        or not _has_fixable_header(arm1, first1)
        or _has_header_comments(
            comments,
            range(statement.lineno, first0.lineno),
            range(end0 + 1, first1.lineno),
            range(end1 + 1, end + 1),
        )
    ):
        return None
    case0_lineno = _case_keyword_line(statement.lineno, arm0.pattern.lineno, source_lines, subject=statement.subject)
    case1_lineno = _case_keyword_line(end0 + 1, arm1.pattern.lineno, source_lines)
    if case0_lineno is None or case1_lineno is None:
        return None
    dedented0 = _dedent_body(
        source_lines,
        inside_strings,
        first_stmt=first0,
        body_end=end0,
        margin=margin,
        case_indent=(case0_indent := _indentation(source_lines[case0_lineno - 1])),
        target_indent=case0_indent,
    )
    dedented1 = _dedent_body(
        source_lines,
        inside_strings,
        first_stmt=first1,
        body_end=end1,
        margin=margin,
        case_indent=_indentation(source_lines[case1_lineno - 1]),
        target_indent=margin,
    )
    if dedented0 is None or dedented1 is None:
        return None
    return header + "".join(dedented0) + "".join(dedented1)


def _build_skipped_class_replacement(
    statement: ast.Match,
    source_lines: Sequence[str],
    *,
    header: str,
    margin: str,
    comments: frozenset[int],
    inside_strings: frozenset[int],
    end: int,
) -> str | None:
    arm0, arm1 = statement.cases
    first1 = arm1.body[0]
    end0, end1 = arm0.body[-1].end_lineno, arm1.body[-1].end_lineno
    if (
        end0 is None
        or end1 is None
        or not _has_fixable_header(arm1, first1)
        or _has_header_comments(comments, range(statement.lineno, first1.lineno), range(end1 + 1, end + 1))
        or (case1_lineno := _case_keyword_line(end0 + 1, arm1.pattern.lineno, source_lines)) is None
    ):
        return None
    dedented1 = _dedent_body(
        source_lines,
        inside_strings,
        first_stmt=first1,
        body_end=end1,
        margin=margin,
        case_indent=(case1_indent := _indentation(source_lines[case1_lineno - 1])),
        target_indent=case1_indent,
    )
    if dedented1 is None:
        return None
    return header + "".join(dedented1)


def _has_header_comments(comments: frozenset[int], *spans: range) -> bool:
    return any(not comments.isdisjoint(span) for span in spans)


def _has_fixable_header(arm: ast.match_case, first_stmt: ast.stmt) -> bool:
    header_end = arm.guard.end_lineno if arm.guard is not None else arm.pattern.end_lineno
    return (
        header_end is not None
        and first_stmt.lineno > header_end
        and not isinstance(first_stmt, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
    )


def _dedent_body(
    source_lines: Sequence[str],
    inside_strings: frozenset[int],
    *,
    first_stmt: ast.stmt,
    body_end: int,
    margin: str,
    case_indent: str,
    target_indent: str,
) -> tuple[str, ...] | None:
    body_indent = source_lines[first_stmt.lineno - 1][: first_stmt.col_offset]
    nested_indent = (
        not margin.strip()
        and not body_indent.strip()
        and case_indent.startswith(margin)
        and len(case_indent) > len(margin)
        and body_indent.startswith(case_indent)
        and len(body_indent) > len(case_indent)
    )
    if source_lines[body_end - 1].rstrip("\r\n").endswith("\\") or not nested_indent:
        return None
    dedented: list[str] = []
    for line_no, line in enumerate(source_lines[first_stmt.lineno - 1 : body_end], start=first_stmt.lineno):
        if line_no in inside_strings or not line.strip():
            dedented.append(line)
        elif line.startswith(body_indent):
            dedented.append(target_indent + line.removeprefix(body_indent))
        else:
            return None
    return tuple(dedented)


def _case_keyword_line(
    start_line: int,
    pattern_line: int,
    source_lines: Sequence[str],
    *,
    subject: ast.expr | None = None,
) -> int | None:
    if start_line > pattern_line:
        return None
    gate_line = 0
    gate_col = 0
    seen_colon = subject is None
    if subject is not None:
        if subject.end_lineno is None or subject.end_col_offset is None:
            return None
        gate_line = subject.end_lineno
        gate_col = len(source_lines[gate_line - 1].encode("utf-8")[: subject.end_col_offset].decode("utf-8"))
    snippet = "".join(source_lines[start_line - 1 : pattern_line])
    offset = start_line - 1
    for token in tokenize.generate_tokens(io.StringIO(snippet).readline):
        abs_line = token.start[0] + offset
        if not seen_colon:
            if token.string == ":" and (abs_line > gate_line or (abs_line == gate_line and token.start[1] >= gate_col)):
                seen_colon = True
            continue
        if token.type == tokenize.NAME and token.string == "case":
            return abs_line
    return None


def _indentation(line: str) -> str:
    return line[: len(line) - len(line.lstrip())]
