import ast
from dataclasses import dataclass
import re
from typing import TYPE_CHECKING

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
    own = context.path.resolve()
    return names_reached(context.tree, wanted).union(
        *(_names_used_in_file(path, wanted) for path in files if path.resolve() != own)
    )


def _names_used_in_file(path: Path, names: frozenset[str]) -> frozenset[str]:
    if path.suffix != ".py":
        return names
    try:
        source = read_python_source(path)
        tree = ast.parse(source)
    except OSError, SyntaxError, ValueError, RecursionError:
        return names
    return names if names.isdisjoint(_WORD.findall(source)) else names_reached(tree, names)


def names_reached(tree: ast.Module | None, names: frozenset[str]) -> frozenset[str]:
    if tree is None:
        return names
    reached: set[str] = set()
    for node in nodes(tree, ast.alias, ast.Attribute, ast.Constant):
        match node:
            case ast.alias(name=name) | ast.Attribute(attr=name):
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
    own_lines = range(function.lineno, (function.end_lineno or function.lineno) + 1)
    comments = comment_line_numbers(context.source)
    prose = [
        *(context.source_lines[line - 1] for line in comments.intersection(own_lines)),
        ast.get_docstring(function, clean=False) or "",
    ]
    return (
        all(
            option.parameter.annotation is not None
            and not any(isinstance(node, ast.Name) for node in walk_ast(option.default))
            and option.parameter.lineno not in comments
            and (option.default.end_lineno or 0) not in comments
            for option in options
        )
        and not any("default" in text.lower() for text in prose)
        and not has_accepted_type_errors(context.path)
    )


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
