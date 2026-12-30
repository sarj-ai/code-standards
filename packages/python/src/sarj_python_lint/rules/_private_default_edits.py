import ast
from dataclasses import dataclass
from itertools import takewhile
import re
from typing import TYPE_CHECKING, Final

from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint._repository_words import files_with_any_word
from sarj_python_lint._source import read_python_source
from sarj_python_lint._type_baseline import has_accepted_type_errors
from sarj_python_lint.rule_base import AutofixPolicy, Fix, TextEdit
from sarj_python_lint.rules._ast_index import nodes, walk as walk_ast
from sarj_python_lint.rules._comments import comment_line_numbers


if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext


_WORD = re.compile(r"\w+")
_ABSENCE: Final = re.compile(
    r"default|omit|optional|unless|given|missing|absent|left out|leave|not set|passed|provided|specified|noqa|ignore",
    re.IGNORECASE,
)
_FILE_EXEMPTION: Final = re.compile(r"#\s*(?:ruff|flake8)\s*:\s*noqa", re.IGNORECASE)


type Function = ast.FunctionDef | ast.AsyncFunctionDef


@dataclass(frozen=True, slots=True)
class UnusedDefault:
    parameter: ast.arg
    default: ast.expr


def names_used_in_repository(context: PythonFileContext, names: tuple[str, ...]) -> frozenset[str]:
    wanted = frozenset(names)
    files = files_with_any_word(context.path, names)
    if files is None:
        return wanted
    return names_reached(context.tree, wanted).union(*(_names_used_in_file(path, wanted) for path in files))


def _names_used_in_file(path: Path, names: frozenset[str]) -> frozenset[str]:
    if path.suffix != ".py":
        return names
    try:
        tree = ast.parse(read_python_source(path))
    except OSError, SyntaxError, ValueError, RecursionError:
        return names
    return names_reached(tree, names)


def names_reached(
    tree: ast.Module | None, names: frozenset[str], *, attributes_are_known: bool = False
) -> frozenset[str]:
    if tree is None:
        return names
    reached: set[str] = set()
    for node in nodes(tree, ast.alias, ast.Attribute, ast.Constant):
        match node:
            case ast.alias(name=name):
                reached.add(name)
            case ast.Attribute(attr=name) if not attributes_are_known:
                reached.add(name)
            case ast.Constant(value=str(text)):
                reached.update(_WORD.findall(text))
            case _:
                pass
    return names & reached


def build_fix(
    function: Function, options: Sequence[UnusedDefault], context: PythonFileContext, *, proven: bool
) -> tuple[Fix, ...]:
    edits = [_deletion(option.parameter, option.default, context) for option in options]
    if None in edits:
        return ()
    return (
        Fix(
            "Delete the default",
            AutofixPolicy.SAFE if proven and _is_settled(function, options, context) else AutofixPolicy.SUGGESTION,
            python_source_hash(context.source),
            tuple(edit for edit in edits if edit is not None),
        ),
    )


def _is_settled(function: Function, options: Sequence[UnusedDefault], context: PythonFileContext) -> bool:
    return (
        all(_is_plain(option) for option in options)
        and not _prose_explains_defaults(function, options, context)
        and _FILE_EXEMPTION.search(context.source) is None
        and not has_accepted_type_errors(context.path)
    )


def _is_plain(option: UnusedDefault) -> bool:
    annotation = option.parameter.annotation
    if annotation is None or any(isinstance(node, ast.Name | ast.Lambda) for node in walk_ast(option.default)):
        return False
    return not _is_none(option.default) or _accepts_none(annotation)


def _accepts_none(annotation: ast.expr) -> bool:
    match annotation:
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            return _accepts_none(left) or _accepts_none(right)
        case _:
            return _is_none(annotation)


def _is_none(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and node.value is None


def _prose_explains_defaults(function: Function, options: Sequence[UnusedDefault], context: PythonFileContext) -> bool:
    comments = comment_line_numbers(context.source)
    last = max((option.default.end_lineno or option.default.lineno for option in options), default=function.lineno)
    if not comments.isdisjoint(range(function.lineno, max(function.body[0].lineno, last + 1))):
        return True
    above = takewhile(
        lambda line: line in comments or not context.source_lines[line - 1].strip(), range(function.lineno - 1, 0, -1)
    )
    inside = comments.intersection(range(function.lineno, (function.end_lineno or function.lineno) + 1))
    prose = "\n".join(
        (
            *(context.source_lines[line - 1].partition("#")[2] for line in (*above, *inside)),
            ast.get_docstring(function, clean=False) or "",
        )
    )
    named = {option.parameter.arg for option in options}
    return _ABSENCE.search(prose) is not None or not named.isdisjoint(_WORD.findall(prose))


def _deletion(parameter: ast.arg, default: ast.expr, context: PythonFileContext) -> TextEdit | None:
    match parameter, default:
        case ast.arg(end_lineno=int() as line, end_col_offset=int() as start), ast.expr(
            end_lineno=int() as end_line, end_col_offset=int() as end
        ) if _effect_free(default) and line == default.lineno:
            pass
        case _:
            return None
    if context.source_lines[line - 1].encode()[start : default.col_offset].strip() != b"=" or (
        end_line > line and not comment_line_numbers(context.source).isdisjoint(range(line, end_line + 1))
    ):
        return None
    return TextEdit(line, start + 1, end_line, end + 1, "")


def _effect_free(default: ast.expr) -> bool:
    match default:
        case ast.Call(func=ast.Name(id="frozenset" | "tuple"), args=[], keywords=[]):
            return True
        case _:
            return not any(isinstance(node, ast.Call | ast.NamedExpr) for node in walk_ast(default))
